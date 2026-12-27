"""Stand-alone offline mock tests for two release routes. No device connection."""
import time, sys, socket, os, json, threading, pathlib
from types import SimpleNamespace
def disabled(*a,**kw):raise RuntimeError("external network disabled")
socket.socket.connect=socket.socket.connect_ex=socket.socket.sendto=socket.create_connection=disabled
sys.modules['robomaster']=None
sys.path.insert(0,str(pathlib.Path.cwd()))
from services.control import driver, server
assert pathlib.Path.cwd() in pathlib.Path(server.__file__).resolve().parents
driver.audit=server.audit=lambda *a,**kw:None
def test(route,loss):
 d=driver.RealEPDriver()
 d.connected=True
 d._running=True
 d._chassis_pos=(0.,0.,0.); d._chassis_yaw=0.;d._frame=object();d._battery=80
 d._last_telemetry_ts=d._att_ts=d._pos_ts=d._last_frame_ts=time.time()
 server._state.update(estop=False,driver=d)
 if hasattr(server,'check_in_flight'):
  d.motion_interlock=server.check_in_flight;d.after_move=server.check_settling
 packet=[];moving=threading.Event(); event=threading.Event()
 def mock(x,y,z):
  # Store only local mock calls. Loss means this simulated receiver never got a zero.
  if any((x,y,z)):moving.set();event.set()
  else:
   packet.append(time.monotonic())
   if len(packet)>loss:moving.clear()
 d.ep=SimpleNamespace(chassis=SimpleNamespace(drive_speed=mock,stop=lambda:None),gripper=SimpleNamespace(pause=lambda:None))
 try:
  assert server.drive_hold(server.DriveReq(x=.1,seq=1))['applied']
  assert event.wait(.5)
  start=time.monotonic()
  if route=='release':res=server.stop_drive(server.StopDriveReq(seq=2))
  elif route=='estop':res=server.estop()
  else:raise ValueError(route)
  while time.monotonic()-start<.53:
   d._att_ts=d._pos_ts=d._last_frame_ts=d._last_telemetry_ts=time.time()
   time.sleep(.01)
  row=dict(route=route,drop_first=loss if loss!=999 else 'all',reply=res,
           zero_attempts=len(packet),mock_zero_received=not moving.is_set(),
           estop=server._state['estop'])
  print(json.dumps(row),flush=True)
 finally:
  if hasattr(server,'_stop_retry'):server._stop_retry.set()
  d._running=d._drive_running=d.connected=False
  if d._drive_thread:d._drive_thread.join(.5)
  server._state['estop']=False
  server._state['driver']=None
for route in ['release','estop']:
 for loss in [0,1,2,999]:test(route,loss)
