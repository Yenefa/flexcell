"""Isolate ROS imports. Load the unedited task executor, never a ROS graph."""
import importlib.util
import re
import sys
import threading
from types import ModuleType, SimpleNamespace as NS
from unittest.mock import patch

from core import A, B, LIB, ROOT, require


def action_type(name):
    """Read the repository's real result constants, not ROS-generated classes."""
    directory = ROOT / 'src/flexcell/flexcell_interfaces/action'
    fields = (directory / (name + '.action')).read_text(encoding='utf-8').split('---')[1]
    constants = {k: int(v) for k, v in re.findall(
        r'^uint(?:8|16|32)\s+(\w+)\s*=\s*(\d+)', fields, re.M)}
    return NS(Goal=type(name + 'Goal', (NS,), {}), Feedback=NS,
              Result=type(name + 'Result', (NS,), constants))


def stamped():
    return NS(header=NS(), pose=NS(position=NS(), orientation=NS()))


def unsupported(*args, **kwargs):
    raise AssertionError('RBG-1 forbids live ROS calls or I/O')


def executor_type():
    """Load just the class using temporary module doubles (removed on exit)."""
    stubs = {}

    def module(name, *symbols, **values):
        for i in range(1, len(name.split('.')) + 1):
            part = '.'.join(name.split('.')[:i])
            if part != 'flexcell_skills':
                stubs.setdefault(part, ModuleType(part))
        vars(stubs[name]).update({s: unsupported for s in symbols})
        vars(stubs[name]).update(values)

    module('unique_identifier_msgs.msg', 'UUID')
    module('rclpy.action', 'ActionClient', 'ActionServer', 'CancelResponse', 'GoalResponse')
    module('rclpy.callback_groups', 'ReentrantCallbackGroup')
    module('rclpy.executors', 'MultiThreadedExecutor')
    module('rclpy.node', Node=type('OfflineNode', (), {}))
    module('rclpy.qos', 'QoSDurabilityPolicy', 'QoSProfile', 'QoSReliabilityPolicy')
    module('geometry_msgs.msg', PoseStamped=stamped)
    module('std_msgs.msg', 'String')
    names = ('Observe', 'PickObject', 'PlaceObject', 'RunComposite', 'RunDemo',
             'RunPickPlace', 'VerifyObject')
    module('flexcell_interfaces.action', **{n: action_type(n) for n in names})
    module('flexcell_interfaces.msg', 'ZoneState')
    module('flexcell_interfaces.srv', 'QueryCarry')
    module('flexcell_skills.common', 'JsonlLog', 'wait_future',
           new_evidence=lambda scenario, seq: (scenario, 'offline-demo'),
           crash_detail=lambda exc: 'offline executor exception: %r' % exc)
    with patch.dict(sys.modules, stubs):
        spec = importlib.util.spec_from_file_location('_rbg_task', LIB / 'task_fsm_server.py')
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.TaskFsmServer


class MemoryLog(list):
    def write(self, row):
        self.append(row)


class Handle:
    is_cancel_requested = False

    def __init__(self):
        self.request = NS(scenario_id='week1_demo_v1')
        self.terminal = None

    def succeed(self):
        self.terminal = 'success'

    def abort(self):
        self.terminal = 'aborted'

    def canceled(self):
        self.terminal = 'canceled'


def node_for(server, policy, seed, dispatch):
    # Same seam as flexcell_skills/test/test_executor_integration.py::_make_fsm.
    # __init__ would create ROS nodes, so it is intentionally not called.
    node = server.__new__(server)
    world, constraints = seed
    node._policy = policy
    node._obj_a, node._obj_b = A, B
    node._zones = {z['id']: tuple(z['center'][k] for k in 'xyz')
                   for z in world['world_state']['zones']}
    node._budget = constraints.recovery_budget
    node._demo_tol = node._tol = constraints.verify_tolerance_m
    node._seq = 0
    node._admission = threading.Lock()
    node.get_logger = lambda: NS(error=lambda *args: None, warn=lambda *args: None)
    node.get_parameter = lambda name: NS(value='')
    node._publish_task_state = lambda state: None
    node._demo_log, node._log = MemoryLog(), MemoryLog()
    node._decision_log, node._episodes = MemoryLog(), MemoryLog()
    node._cli_observe, node._cli_pick = 'O', 'P'
    node._cli_place, node._cli_verify = 'L', 'V'
    node._demo_call = dispatch
    require(node._budget == 1, 'wrong primary trial budget')
    return node
