# Evidence-bound task recovery

The executor can reject a blind retry even when its policy assigns confidence
1.0, the destination is clear, and one attempt remains. Both native task
actions and each in-process composite component use this check. No model call,
new transport, or simulator is needed by the predicate.

## Permit for a second grasp

1. Count actual prior PICKs **per target**; never trust an attempt number in
   a proposal. The failed action must have returned a typed failure (outcome
   1) with error 22, 23, or 30 and have another attempt left.
2. Accept only a same-target OBSERVE next. Its success must have a nonempty
   evidence id not previously seen in this task. Reusing an old reply fails
   even when the numeric pose looks plausible. Revisions track object motion,
   so the revision need not change for this refresh to be valid.
3. Re-evaluate the refreshed world and destination before dispatch. Only the
   interrupted target can be retried. A second failure consumes the next
   attempt; a different target, WAIT or a model reason cannot erase it.

WAIT and ABORT dispatch no skill. A failed or unknown PLACE is not repeated.
A failed independent completion check may resume a normal first PICK after
a fresh observation of a measured mismatch. A post-placement VERIFY mismatch
may use OBSERVE and a separate remeasurement even if that observation failed:
the verifier samples independently. This exception never licenses motion.

The old world gate, destination occupancy and measured postconditions still
run. Hybrid routing checks each proposal before selecting it. If both model
paths propose an invalid retry, the existing FSM fallback can propose a
legitimate refresh. The executor checks the final proposal again. A direct,
unsafe model proposal is rejected, never silently converted to a grasp.

## Isolating an ambiguous skill action

An unconfirmed SendGoal or missing terminal response leaves the shared task
transport blocked. A steady-clock timer polls the **same** future, requests
cancel once on late acceptance, and reads results only for that goal.
An existing cancellation is not sent again. Retransmitted GetResult requests
are bounded; at the cap the existing futures remain observable. Goal status
4/5/6 is terminal. VERIFY mismatch is a successful measurement with a
failed skill-level verdict, not a successful placement.

The timer cannot run the release path concurrently with a task holding
admission. It requires a terminal status or explicit rejection **and** a
fresh, explicitly disengaged carry snapshot. Unknown or engaged carry
retains the hold; failed tasks do not become successful retroactively.
An ambiguous send without a usable future or permanently unreadable result
has no automatic release. Do not bypass the latch or treat a restart as a
verified reset. The latch lives in this task-server process, not across
restarts or in direct clients of downstream skills.

This does not prove a physical stop, home pose, gripper opening or lack of
downstream queued motion. It does not release a held object, actuate any
reset, establish sensor freshness from an id alone, or recover from every
device fault. An operator must independently assess ambiguous states.

Operational evidence:
- `decisions.jsonl`: original proposal, dispatch verdict, typed refusal,
  trigger id and refresh id. Dispatch here means the executor authorized the
  skill path, not a guarantee of ROS acceptance.
- `task_fsm.jsonl` / `demo_runs.jsonl`: observation verdicts and evidence,
  including the re-observation before a second VERIFY.
- `skill_transport.jsonl`: hold, late acceptance/rejection, cancellation,
  terminal result, carry and clearance transitions keyed by run and label.
- Episode `final_state.transport_hold`: snapshot at task completion or null.

ROS contracts: [Jazzy GoalStatus](https://github.com/ros2/rcl_interfaces/blob/jazzy/action_msgs/msg/GoalStatus.msg),
[rclpy action client](https://github.com/ros2/rclpy/blob/jazzy/rclpy/rclpy/action/client.py),
[steady-clock timer support](https://github.com/ros2/rclpy/blob/jazzy/rclpy/rclpy/node.py).


### Carry is part of the completion contract

A VERIFY issued while carrying any object cannot establish an independent
placement. Reject it before dispatch. A legitimate Resume probe on an empty
arm still takes one independent measurement and can finish without motion.
An observation during a VERIFY retry normally does not guide motion; if it
confirms the arm is engaged, however, it must not be silently discarded.

A non-canceled failure after a PICK or PLACE attempt, or an observation that
found carry engaged, now also checks the backend before advertising IDLE.
Failure holds are labeled `FAILURE`; the two existing ROS cancellation flags
remain cancellation-only. A fresh explicit false clears the latch; missing
or contradictory replies are not a clear arm. A policy receives a private
copy of the world so an accidental mutation cannot affect the next gate.
This is an executor invariant, not process isolation of arbitrary code.

## Optional observation expiry at PICK

The task server accepts a read-only startup parameter `max_world_age_s`
(seconds). **Default 0.0** retains historical traces, including unstamped test
fixtures. Set a positive numeric value in the task node's ROS parameter
overrides to require the checks below. There is no learned default or claim
that a particular bound is sufficient for hardware. An invalid value fails
startup instead of silently disabling the gate.

For each successful observation:

- Only the simulation v2 world in the `world` frame is understood. Every
  available object needs a finite, nonnegative `pose_age_s`. The original
  response is inspected before JSON rounds small numbers. A nonzero ROS
  header stamp must lie between the observing task's request and receipt.
- The **host** bound is the largest available pose age, rounded up to ns,
  plus the host-monotonic delay since immediately before the OBSERVE call.
  This intentionally overcounts discovery and response delay because the
  sampling instant inside ObserveServer is unavailable.
- The **ROS** bound is the task node's current ROS time minus the world
  header's ROS stamp. These clocks are never subtracted across domains.
  Both bounds must fit the same inclusive limit. Sampled backward jumps,
  a missing reading or a zero ROS clock invalidate the lease. Unsampled
  clock jumps and a producer that sends a fabricated age cannot be detected.

The static age check remains in the shared world gate. The elapsed-time
check applies **before each new PICK**, not to an already-carried payload.
It runs after the policy and again immediately after service discovery
before SendGoal. A rejected pre-send check creates one refused decision,
no synthetic skill result, no retry and no additional motion. A new
observation binds a new lease even if the pose revision is unchanged.
An empty-arm Resume VERIFY is still a separate measurement.

Inspect `age_guard` in the decision log for request, receipt, policy and
pre-send readings, the two computed ages and the refusal, if any. Invalid
raw observations instead fail the observation contract in the run log.
This checks **age since simulator stream reception**, not camera capture
freshness. It tests the dispatch instant, not later execution or continuous
world validity. A paused simulator cannot buy extra host time. The source
and the task server must share the ROS time basis; clock skew or transport
lag may conservatively block a legitimate action.

References: [ROS clock design](https://design.ros2.org/articles/clock_and_time.html),
[Jazzy read-only parameter descriptor](https://github.com/ros2/rcl_interfaces/blob/jazzy/rcl_interfaces/msg/ParameterDescriptor.msg).

## Verification

From `src/flexcell/flexcell_skills`, Python with pytest, no ROS:

```sh
python3 -m pytest -q test/test_recovery_guard.py test/test_skill_transport.py \
  test/test_goal_response.py test/test_action_result.py test/test_recovery.py \
  test/test_decision_policy.py test/test_hybrid_policy.py test/test_resume_policy.py \
  test/test_observation_lease.py test/test_safety_gate.py
```

With the project's Jazzy interfaces and dependencies built and sourced, add:

```sh
python3 -m pytest -q test/test_task_recovery_integration.py \
  test/test_executor_integration.py test/test_composite_server.py \
  test/test_task_observation_lease.py
```

The integration tests exercise the task executor with controlled action
clients; even with genuine ROS messages these are **not** Gazebo or robot
runs. For a runtime release, separately check a clean cycle, one injected
failure with a new observation, and a delayed action response in an isolated
simulation. Preserve action and carry evidence; never infer physical recovery
from a replay or a mock.
