"""Embodied Program Runtime (L3/L4/L5) for the FlexCell workcell.

The whole point of this package is a *structure*: an agent authors a small
program with control flow, the program runs in an isolated child process and
can only talk to the robot through one capability pipe, and every capability
call is admitted by the independent safety layer before anything moves.

Layers (see docs/evolution/ARCHITECTURE.md):

    L5 author   -> program text           flexcell_agent.author
    L4 runtime  -> sandboxed execution    flexcell_agent.runtime (+ worker.py)
    L3 broker   -> registry + safety gate flexcell_agent.broker
    L2 safety   -> admit() / verify()     flexcell_safety  (NOT here)

Hard rules enforced by this package:

* Nothing here imports rclpy at module import time: the ROS backend is
  imported lazily inside RosBackend.execute(), so the runtime, the broker
  and the author can be unit-tested and benchmarked with no ROS at all.
* Nothing here imports flexcell_safety.layer at module import time either:
  the broker talks to any object that implements admit()/verify(), so a fake
  can stand in while the safety layer is still being written.
* The program never gets a ROS handle, a file handle or a socket: it runs in
  a child process started as "python3 -I -S" with an empty environment and a
  restricted __import__, and its only capability calls are JSON lines on a
  pipe that the parent validates, budgets and can kill.

This module deliberately imports nothing (importing the package stays
side-effect free).
"""

__all__ = [
    'author',
    'broker',
    'capabilities',
    'layout',
    'records',
    'runtime',
    'sandbox',
]
