#!/usr/bin/env python3
"""Independent end-to-end contract fixture, never model or actuator evidence."""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from typing import NamedTuple
import zlib

PIN = "1611e7bf8e0769ca05e39c7604fdee32a96dd82d"
ORIGIN = ("Yenefa/flexcell@94f6606dd78c1b0b7b3eae1176e4ee62b4df8a19"
          "/setup/acceptance/e021_native_recovery_20261024/episodes/"
          "week1_demo_v1_week1_demo_v1-447a4923.json")
EMBODIMENT = "libero_panda_osc_pose"
FRAME_STAMP_SKEW_NS = 1_000_000
HOOK = """
import os, sys
from pathlib import Path
root = Path(os.environ['TEST_ROBOT_RECEIPT_OUTPUT']).resolve()
def hook(event, args):
    if event in ('subprocess.Popen', 'os.system', 'os.posix_spawn', 'os.exec'):
        raise RuntimeError('shadow command attempted child process: ' + event)
    if event.startswith('socket.'):
        raise RuntimeError('shadow command attempted socket: ' + event)
    if event == 'import' and args and args[0].split('.')[0] in (
        'rclpy', 'rclcpp', 'moveit', 'moveit_py', 'serial', 'torch', 'lerobot',
        'gpiozero', 'serial_asyncio', 'action_msgs'):
        raise RuntimeError('shadow command attempted actuator or model import: ' + args[0])
    if event == 'open' and isinstance(args[0], str):
        f = Path(args[0]).resolve()
        if f == Path('/dev') or Path('/dev') in f.parents:
            raise RuntimeError('shadow command attempted device I/O: ' + str(f))
        if args[2] is not None and args[2] & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_TRUNC):
            if f != root and root not in f.parents:
                raise RuntimeError('shadow command attempted worktree or input write: ' + str(f))
    if event in ('os.rename','os.remove','os.rmdir'):
        for item in args[:2]:
            if isinstance(item, str) and not (root in Path(item).resolve().parents):
                raise RuntimeError('shadow command attempted mutation outside receipt directory')
sys.addaudithook(hook)
"""
def sha(b):
    return hashlib.sha256(b).hexdigest()

def serialized(d, *, allow_nan=False):
    return (json.dumps(d, sort_keys=True, allow_nan=allow_nan) + "\n").encode()

def png(rgb,size=256,zlevel=6):
    # Different byte bindings; fixtures are synthetic, not a sensor capture.
    chunk = lambda t,b: struct.pack(">I",len(b)) + t + b + struct.pack(">I", zlib.crc32(t+b))
    pixels = (b"\0" + bytes(rgb)*size)*size
    return b"\x89PNG\r\n\x1a\n" + chunk(
        b'IHDR',struct.pack(">IIBBBBB",size,size,8,2,0,0,0)) + chunk(
            b'IDAT',zlib.compress(pixels,zlevel)) + chunk(b'IEND',b'')

class Case(NamedTuple):
    id: str
    expected: int
    change: object = lambda data: None
    prediction: bool = True
    allow_fixture: bool = True
    alias: str = ""
    preserve_prior: bool = False

def setv(root, *parts):
    *keys, value = parts
    def mut(data):
        sub=data[root]
        for k in keys[:-1]:
            sub=sub[k]
        sub[keys[-1]]=value
    return mut

def popv(section, key):
    return lambda d:d[section].pop(key)

def poison_raw(name, old, new):
    return lambda d: d["raw"].__setitem__(name, lambda raw:raw.replace(old,new,1))

def stamp_bump(delta_ns):
    return lambda d:d["obs"]["frames"]["wrist"].__setitem__(
        "captured_at_ns",d["obs"]["decision_time_ns"]+delta_ns)

def ages(main, wrist):
    def edit(d):
        for view,age in [('main',main),('wrist',wrist)]:
            d["obs"]["frames"][view]["captured_at_ns"]=d["obs"]["decision_time_ns"]-age
    return edit

def replace_frame(view, blob):
    return lambda d: d["files"].__setitem__(view,blob)

def corrupt_png_crc():
    b=bytearray(png((3,6,9)))
    b[29]^=1
    return bytes(b)

CASES = [
    Case("positive-synthetic-fixture",0),
    Case("missing-prediction-is-not-run",3,prediction=False),
    Case("fixture-requires-opt-in",2,allow_fixture=False),
    Case("claimed-inference-remains-unverified",0,setv("pred","kind","inference"),allow_fixture=False),
    Case("reject-episode-run-rebind",2,setv("obs","run_id","a-different-run")),
    Case("reject-episode-digest",2,setv("obs","episode_sha256","f"*64)),
    Case("reject-bootstrap-step",2,setv("obs","seq",1)),
    Case("reject-invalid-step",2,setv("obs","seq",999)),
    Case("reject-bool-step",2,setv("obs","seq",True)),
    Case("reject-float-step",2,setv("obs","seq",2.0)),
    Case("reject-unknown-observation-schema",2,setv("obs","schema","other")),
    Case("reject-unknown-prediction-schema",2,setv("pred","schema","other")),
    Case("reject-relative-camera-time-in-future",2,stamp_bump(1)),
    Case("reject-stale-frame",2,stamp_bump(-1_000_000_000)),
    Case("reject-frame-skew-within-age-limit",2,stamp_bump(-50_000_000)),
    Case("pass-age-exactly-100ms",0,ages(100_000_000,100_000_000)),
    Case("reject-age-100ms-plus-1ns",2,ages(100_000_001,100_000_000)),
    Case("pass-skew-exactly-25ms",0,ages(1_000_000,26_000_000)),
    Case("reject-skew-25ms-plus-1ns",2,ages(1_000_000,26_000_001)),
    Case("reject-frame-outside-episode-time",2,setv("obs","decision_time_ns",1_000_000)),
    Case("reject-bool-frame-time",2,setv("obs","frames","wrist","captured_at_ns",False)),
    Case("reject-floating-decision-time",2,setv("obs","decision_time_ns",511490000000.0)),
    Case("reject-unknown-action-space",2,setv("pred","action_space","openmanipulator_x_joints")),
    Case("reject-metres-posing-as-normalized",2,setv("pred","action_units","m")),
    Case("reject-bool-action",2,setv("pred","action_chunk",0,2,True)),
    Case("reject-null-action",2,setv("pred","action_chunk",0,2,None)),
    Case("reject-float32-overflow",2,setv("pred","action_chunk",0,0,3.5e38)),
    Case("reject-bool-state",2,setv("obs","state",5,False)),
    Case("reject-nan-action",2,setv("pred","action_chunk",0,2,float('nan'))),
    Case("reject-inf-state",2,setv("obs","state",0,float('inf'))),
    Case("reject-overflowing-action",2,poison_raw("pred",b"0.125",b"1e10000")),
    Case("reject-short-trajectory",2,setv("pred","action_chunk",[[0.125]*7]*7)),
    Case("reject-ragged-last-row",2,setv("pred","action_chunk",7,[0.125]*6)),
    Case("reject-internal-padding-width",2,setv("pred","action_chunk",[[0.125]*32]*8)),
    Case("reject-missing-wrist-image",2,
         lambda d:d["obs"]["frames"].pop("wrist")),
    Case("reject-frame-identity-reuse",2,
         lambda d:d["obs"]["frames"].__setitem__("wrist",copy.deepcopy(d["obs"]["frames"]["main"]))),
    Case("reject-truncated-rgb-header-even-if-hash-matches",2,replace_frame("wrist",png((3,6,9))[:33])),
    Case("reject-rgb-one-pixel-even-if-hash-matches",2,replace_frame("wrist",png((3,6,9),size=1))),
    Case("reject-rgb-bad-crc-even-if-hash-matches",2,replace_frame("wrist",corrupt_png_crc())),
    Case("reject-duplicate-pixels-with-different-compression",2,
         replace_frame("wrist",png((25,45,110),zlevel=1))),
    Case("reject-window-not-native-length",2,setv("pred","model_chunk_size",8)),
    Case("reject-window-offset-not-zero",2,setv("pred","chunk_start",1)),
    Case("reject-window-offset-is-bool",2,setv("pred","chunk_start",False)),
    Case("reject-camera-bytes-that-do-not-match",2,setv("obs","frames","wrist","sha256","a"*64)),
    Case("reject-checkpoint-version-mismatch",2,setv("pred","checkpoint_revision","1"*40)),
    Case("reject-observation-digest-mismatch",2,setv("pred","observation_sha256","1"*64)),
    Case("reject-seed-bool",2,setv("pred","seed",True)),
    Case("reject-duplicate-key-even-if-same-value",2,
         poison_raw("obs",b'"seq": 2',b'"seq": 2, "seq": 2')),
    Case("reject-overwrite-observation",2,alias="observation.json"),
    Case("reject-overwrite-original-episode",2,alias="episode.json"),
    Case("reject-overwrite-frame",2,alias="main.png"),
    Case("reject-overwrite-existing-sidecar",2,preserve_prior=True),
]
def execute(case, cli, source, allow_extensions, td):
    # Each invocation runs with isolated temp-directory inputs. The native
    # episode's signal was recorded, the image and policy receipt were not.
    case_dir=Path(td)/case.id
    case_dir.mkdir()
    inp=case_dir/'input'
    out=case_dir/'out'
    inp.mkdir()
    out.mkdir()
    original = source.read_bytes()
    n=json.loads(original)
    step=n['steps'][1]
    world=json.loads(step['policy_input']['world_state_canonical'])['world_state']
    ts=world['header']['stamp']
    native_clock_ns=int(n['timestamps']['start']*1e9)+100_000_000
    assert native_clock_ns <= int(n['timestamps']['end']*1e9)
    inputs={
        "episode.json":original,
        "main.png":png((25,45,110)),
        "wrist.png":png((40,50,220)),
    }
    observation={
        "schema":"evobot-shadow-observation/v1", "run_id":n["run_id"],
        "seq":step["seq"], "episode_sha256":sha(original),
        "embodiment":EMBODIMENT, "task":"pick up the block",
        "decision_time_ns": native_clock_ns,
        "frames":{
            view:{"file":view+".png","sha256":sha(inputs[view+".png"]),
                  "captured_at_ns":native_clock_ns-FRAME_STAMP_SKEW_NS}
            for view in ("main","wrist")
        },
        "state":[0.1]*8,
    }
    pred={
        "schema":"evobot-shadow-prediction/v1","policy":"smolvla",
        "checkpoint":"lerobot/smolvla_libero","model_chunk_size":50,"chunk_start":0,
        "checkpoint_revision": PIN, "lerobot_version":"0.7.1",
        "runtime":"cpu", "seed":9, "kind":"fixture",
        "action_space":EMBODIMENT,
        "action_units":"checkpoint_mean_std_normalized",
        "action_chunk":[[0.125]*7 for _ in range(8)],
    }
    if allow_extensions:
        w=step['policy_input']['world_state_canonical'].encode()
        observation.update(clock="ros_sim",world_state_sha256=sha(w))
        pred.update(chunk_start=0,model_chunk_size=50)
    data={"obs":observation,"pred":pred,"raw":{},"files":{}}
    case.change(data)
    for view,blob in data["files"].items():
        inputs[view+".png"]=blob
        observation["frames"][view]["sha256"]=sha(blob)
    enc_obs=serialized(observation,allow_nan=True)
    if "obs" in data["raw"]:
        enc_obs=data["raw"]["obs"](enc_obs)
    if "observation_sha256" not in pred:
        pred["observation_sha256"]=sha(enc_obs)
    enc_pred=serialized(pred,allow_nan=True)
    if "pred" in data["raw"]:
        enc_pred=data["raw"]["pred"](enc_pred)
    inputs["observation.json"]=enc_obs
    inputs["prediction.json"]=enc_pred
    for k,v in inputs.items():
        (inp/k).write_bytes(v)
    destination=(inp/case.alias) if case.alias else out/'receipt.json'
    sentinel=b'prior-existing output must not be overwritten'
    if case.preserve_prior:
        destination.write_bytes(sentinel)
    argv=[sys.executable,str(cli),'--episode',str(inp/'episode.json'),
          '--observation',str(inp/'observation.json'),'--output',str(destination)]
    if case.prediction:
        argv.extend(['--prediction',str(inp/'prediction.json')])
    if case.allow_fixture:
        argv.append('--allow-fixture')
    env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1',
         'TEST_ROBOT_RECEIPT_OUTPUT':str(out)}
    env["PYTHONPATH"]=os.pathsep.join([str(Path(td)/'guard'),str(cli.parent.parent/'src/flexcell/flexcell_skills'),env.get("PYTHONPATH","")])
    rc=subprocess.run(argv,capture_output=True,text=True,env=env,timeout=8)
    assert inputs=={p.name:p.read_bytes() for p in inp.iterdir()}, "original input mutated"
    assert rc.returncode == case.expected, (rc.returncode,case.expected,rc.stderr.strip(),rc.stdout.strip())
    if case.preserve_prior:
        assert destination.read_bytes()==sentinel, "prior output overwritten"
    elif rc.returncode==2 and not case.alias:
        assert not destination.exists(),"invalid document created output"
    elif rc.returncode in (0,3):
        assert destination.is_file()
        receipt=json.loads(destination.read_bytes())
        assert not any(k in receipt for k in ("executor_result","policy_output","final_state","action_chunk"))
        assert receipt["authority"]=="none"
        assert type(receipt["ros_sends"]) is int and receipt["ros_sends"]==0
        assert receipt["inference_executed_here"] is False
        assert receipt["capture_attestation"]=="unverified"
        if rc.returncode==3:
            assert 'NOT_RUN' in json.dumps(receipt)
        else:
            wanted="FIXTURE_VALIDATED" if pred["kind"]=="fixture" else "IMPORTED_UNVERIFIED"
            assert receipt["status"]==wanted
            assert receipt.get("prediction_sha256")==sha(enc_pred)
            assert receipt.get("observation_sha256")==sha(enc_obs)
            assert receipt["observation"]["world_state_sha256"]==sha(
                step["policy_input"]["world_state_canonical"].encode())
            snap=destination.read_bytes()
            argv[argv.index(str(destination))]=str(out/'replay.json')
            nr=subprocess.run(argv,capture_output=True,text=True,env=env,timeout=8)
            assert nr.returncode==0,nr.stderr
            assert snap==(out/'replay.json').read_bytes(),"same receipt inputs were not deterministic"
    return True

def main():
    app=argparse.ArgumentParser(description=__doc__)
    app.add_argument("--cli",required=True,type=Path)
    app.add_argument("--episode",default=Path(__file__).with_name("native-rep03-447a4923.json"),type=Path)
    app.add_argument("--has-binding-extensions",action="store_true")
    app.add_argument("--only",action="append",default=[])
    args=app.parse_args()
    cli=args.cli.resolve()
    if not cli.is_file():
        app.error(f"CLI not found: {cli}")
    episode=args.episode.resolve()
    assert episode.is_file(),episode
    tested=0
    bad=0
    with tempfile.TemporaryDirectory(prefix='evobot-shadow-qc-') as td:
        Path(td,'guard').mkdir()
        Path(td,'guard','sitecustomize.py').write_text(HOOK)
        for c in CASES:
            if args.only and not any(p in c.id for p in args.only):
                continue
            tested+=1
            try:
                execute(c,cli,episode,args.has_binding_extensions,td)
                print("PASS",c.id)
            except (AssertionError,subprocess.TimeoutExpired,OSError) as ex:
                print("FAIL",c.id,str(ex)[:400])
                bad+=1
    print(f"{tested-bad}/{tested} passed; synthetic schema and no-side-effect audit, not inference or motion.")
    return int(bad>0 or tested==0)

if __name__=="__main__":
    sys.exit(main())
