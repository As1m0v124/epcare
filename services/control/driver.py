"""机器人控制服务：驱动层（真机 / 回放）+ 安全约束。

真机模式: 官方 SDK（Python 3.8 env `ep38`），视频流走 TCP 40921 裸 H.264 解码。
回放模式: 循环播放已采集的 EP 实拍帧（开发/演示用，状态标注 replay，不算真机数据）。
"""
import glob
import json
import math
import os
import socket
import threading
import time

import cv2
import numpy as np

from logutil import JsonlLogger
from services.illumination import (
    AutonomyBlocked, MAX_AUTONOMOUS_FRAME_AGE_S, assess_luma, require_visible,
)


def _check_image(frame):
    if frame is None:
        raise AutonomyBlocked()
    try:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        illumination = assess_luma(float(gray.mean()))
    except (ValueError, TypeError, cv2.error) as exc:
        raise AutonomyBlocked() from exc
    require_visible(illumination)


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
PHOTOS = sorted(glob.glob(os.path.join(ROOT, "results", "selfcheck_photos", "photo_*.jpg")))
AUDIT = os.path.join(ROOT, "logs", "control_audit.jsonl")
YAW_CALIB_FILE = os.path.join(ROOT, "data", "yaw_calib.json")
os.makedirs(os.path.dirname(AUDIT), exist_ok=True)
_AUDIT_LOG = JsonlLogger(AUDIT)


def load_yaw_scale() -> float:
    """读取旋转角度补偿系数（默认 1.0，范围 0.80–1.35；实测转角偏小时适当调大）。"""
    env_v = os.environ.get("EP_YAW_SCALE", "").strip()
    if env_v:
        try:
            return round(max(0.80, min(1.35, float(env_v))), 4)
        except ValueError:
            pass
    if os.path.exists(YAW_CALIB_FILE):
        try:
            d = json.load(open(YAW_CALIB_FILE, encoding="utf-8"))
            return round(max(0.80, min(1.35, float(d.get("yaw_scale", 1.0)))), 4)
        except Exception:
            pass
    return 1.0


def save_yaw_scale(scale: float) -> float:
    val = round(max(0.80, min(1.35, float(scale))), 4)
    os.makedirs(os.path.dirname(YAW_CALIB_FILE), exist_ok=True)
    json.dump({"yaw_scale": val, "updated": time.strftime("%Y-%m-%dT%H:%M:%S")},
              open(YAW_CALIB_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return val


def audit(event, **kw):
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **kw}
    _AUDIT_LOG.write(rec)


def unwrap_angle_deg(curr, prev):
    """计算两个角度（度）之间的最短有符号差值（范围 [-180, 180)）。"""
    return ((float(curr) - float(prev) + 180.0) % 360.0) - 180.0


def calc_move_timeout(x, y, z, speed=0.5, z_speed=90.0):
    """按移动距离/转角与速度动态计算底盘动作 SDK 超时（秒），避免慢速长步误超时。"""
    sp = max(0.1, min(1.5, float(speed)))
    zs = max(10.0, min(180.0, float(z_speed)))
    t_lin = math.hypot(float(x), float(y)) / sp
    t_rot = abs(float(z)) / zs
    return round(max(10.0, min(30.0, max(t_lin, t_rot) * 2.0 + 6.0)), 1)


def estimate_progress(start, end, x, y, z):
    """Project anchor-frame odometry into the commanded axis, using the homing convention."""
    if not start or not end or not all(math.isfinite(v) for v in (*start, *end, x, y, z)):
        return None
    dx, dy = end[0] - start[0], end[1] - start[1]
    yaw_delta = unwrap_angle_deg(end[2], start[2])
    distance = math.hypot(x, y)
    if distance > 0 and not z:
        direction = math.radians(start[2]) + math.atan2(y, x)
        along = dx * math.cos(direction) + dy * math.sin(direction)
        across = dy * math.cos(direction) - dx * math.sin(direction)
        if abs(across) > 0.03 or abs(yaw_delta) > 3 or not 0.01 <= along <= distance - 0.05:
            return None
        return {"unit": "m", "completed": round(along, 4), "remaining": round(distance - along, 4),
                "cross_track_m": round(across, 4), "end_pose": list(end)}
    if not distance and 0 < abs(z) <= 135 and math.hypot(dx, dy) <= 0.03:
        turned = yaw_delta if z < 0 else -yaw_delta
        if 1 <= turned <= abs(z) - 5:
            return {"unit": "deg", "completed": round(turned, 2), "remaining": round(abs(z) - turned, 2),
                    "end_pose": list(end)}
    return None


class BaseDriver:
    mode = "base"

    def connect(self):
        raise NotImplementedError

    def close(self):
        pass

    def state(self):
        return {"mode": self.mode, "connected": False}

    def frame_jpeg(self):
        return None

    def require_visibility(self):
        raise AutonomyBlocked()

    def move(self, x, y, z):
        raise NotImplementedError

    def stop(self):
        pass

    def grab(self, action):
        raise NotImplementedError

    def arm_move(self, x_mm, y_mm):
        raise NotImplementedError


class ReplayDriver(BaseDriver):
    """开发用回放：循环展示历史实拍帧，动作只记录日志（明确标注 replay）。"""

    mode = "replay"

    def __init__(self):
        self.connected = False
        self._idx = 0
        self._frames = []
        self._thread = None
        self._running = False
        self.last_cmd = None

    def connect(self):
        self._frames = [cv2.imread(p) for p in PHOTOS if cv2.imread(p) is not None]
        self.connected = True
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        audit("connect", mode="replay", frames=len(self._frames))
        return True

    def _loop(self):
        while self._running:
            time.sleep(0.4)

    def close(self):
        self._running = False
        self.connected = False

    def state(self):
        return {"mode": "replay", "connected": self.connected, "frames": len(self._frames),
                "last_cmd": self.last_cmd}

    def require_visibility(self):
        # Check the current replay image without advancing to the next frame.
        _check_image(self._frames[self._idx] if self._frames else None)

    def frame_jpeg(self):
        if not self._frames:
            return None
        self._idx = (self._idx + 1) % len(self._frames)
        ok, buf = cv2.imencode(".jpg", self._frames[self._idx])
        return buf.tobytes() if ok else None

    def move(self, x, y, z, wait=True, speed=0.5, z_speed=90, timeout=None, target_yaw=None):
        self.last_cmd = {"move": [x, y, z, speed, z_speed], "timeout": timeout,
                         "target_yaw": target_yaw, "ts": time.time()}
        audit("move", mode="replay", x=x, y=y, z=z, wait=wait, speed=speed, z_speed=z_speed,
              timeout=timeout, target_yaw=target_yaw)
        return True

    def drive_hold(self, x, y, z, seq=None):
        self.last_cmd = {"drive_hold": [x, y, z], "seq": seq, "ts": time.time()}
        audit("drive_hold", mode="replay", x=x, y=y, z=z, seq=seq)
        return True

    def stop_drive(self, seq=None):
        self.last_cmd = {"stop_drive": True, "seq": seq, "ts": time.time()}
        audit("stop_drive", mode="replay", seq=seq)
        return True

    def stop(self):
        self.last_cmd = {"stop": True, "ts": time.time()}
        audit("stop", mode="replay")

    def grab(self, action, power=80):
        self.last_cmd = {"grab": action, "power": power, "ts": time.time()}
        audit("grab", mode="replay", action=action, power=power)
        return True

    def arm_move(self, x_mm, y_mm, wait=True):
        self.last_cmd = {"arm": [x_mm, y_mm], "ts": time.time()}
        audit("arm", mode="replay", x=x_mm, y=y_mm, wait=wait)
        return True

    def arm_hold(self, dx_mm, dy_mm):
        self.last_cmd = {"arm_hold": [dx_mm, dy_mm], "ts": time.time()}
        audit("arm_hold", mode="replay", dx=dx_mm, dy=dy_mm)

    def stop_arm(self):
        self.last_cmd = {"stop_arm": True, "ts": time.time()}
        audit("stop_arm", mode="replay")


class RealEPDriver(BaseDriver):
    """真机驱动：SDK 控制 + TCP 40921 视频流解码。"""

    mode = "real"

    def __init__(self):
        self.ep = None
        self.connected = False
        self.last_error = ""
        self._frame = None
        self._visibility_sample = None
        self._frame_seq = 0
        self._jpeg_cache = None
        self._jpeg_seq = -1
        self._jpeg_lock = threading.Lock()
        self._video_thread = None
        self._running = False
        self._battery = None
        self._arm_pos = None
        self._arm_ts = self._grip_ts = 0.0
        self._gripper_status = None
        self._gripper_timer = None
        self._chassis_pos = None
        self._chassis_yaw = None
        self._pos_ts = 0.0
        self._att_ts = 0.0
        self._lock = threading.Lock()         # 底盘动作/连接锁
        self._arm_lock = threading.Lock()     # 机械臂独立锁（绝不阻塞底盘遥控）
        self._gripper_lock = threading.Lock() # 机械爪独立轻锁（直发 4 字节指令，~25ms 返回）
        self._drive_state_lock = threading.Lock()
        self._cancel_move = threading.Event()
        self._drive = (0.0, 0.0, 0.0)
        self._drive_seq = 0
        self._drive_seq_ts = 0.0
        self._drive_active = False
        self._drive_running = False
        self._drive_thread = None
        self._drive_deadline = 0.0
        self._arm_dir = (0, 0)
        self._arm_running = False
        self._arm_thread = None
        self._arm_deadline = 0.0
        # 实测 EP 固件对 0x33/0x13 不回 ACK 会白等 3s，默认直接走独立锁快步进（可设 EP_ARM_DIRECT=1 开启）
        self._arm_direct_ok = os.environ.get("EP_ARM_DIRECT", "0") == "1"
        self._last_frame_ts = 0.0
        self._last_telemetry_ts = 0.0
        self._last_cmd_ts = 0.0
        self._keepalive_thread = None
        self._reconnecting = False
        self.connection_generation = 0
        self._keepalive_failures = 0
        self._keepalive_interval = max(5.0, float(os.environ.get("EP_KEEPALIVE_INTERVAL", "15")))
        self._keepalive_stale = max(10.0, float(os.environ.get("EP_KEEPALIVE_STALE", "45")))
        self._yaw_scale = load_yaw_scale()

    # ---------- 连接 ----------
    def connect(self):
        from robomaster import config, robot

        self._visibility_sample = None
        self.connection_generation += 1

        ep_ip = os.environ.get("EP_IP", "").strip()
        if ep_ip:
            config.ROBOT_IP_STR = ep_ip  # 跳过自动扫描，直接连指定 IP
        self.ep = robot.Robot()
        try:
            self.ep.initialize(conn_type=os.environ.get("EP_CONN", "sta"))
        except Exception as e:
            self.ep = None
            self.connected = False
            self.last_error = f"未发现机器人（请确认已开机、路由器模式、同一 Wi-Fi）: {e!r}"
            raise RuntimeError(self.last_error) from e
        self.connected = True
        now = time.time()
        self._last_telemetry_ts = now
        self._last_cmd_ts = now
        self._keepalive_failures = 0
        audit("connect", mode="real", version=self.ep.get_version(), sn=self.ep.get_sn())
        self._start_video()
        self._sub_battery()
        self._sub_arm()
        self._sub_gripper()
        self._sub_chassis()
        self._start_drive_loop()
        self._start_keepalive()
        return True

    def _start_video(self):
        try:
            self.ep.camera._stream_sdk(1, "360p")
            self.ep.camera._video_stream(1, "360p")
            ip, port = self.ep.camera.video_stream_addr
            self._last_frame_ts = time.time()
            self._running = True
            self._video_thread = threading.Thread(target=self._video_loop, args=(ip, port), daemon=True)
            self._video_thread.start()
        except Exception as e:
            self.last_error = f"video start failed: {e!r}"
            audit("video_error", error=self.last_error)

    def _video_loop(self, ip, port):
        import av

        first = True
        while self._running:
            try:
                # 首次不重复开流（connect 里已发过）；重连时才补发，避免重复命令卡死
                if not first:
                    try:
                        self.ep.camera._video_stream(1, "360p")
                    except Exception:
                        pass
                first = False
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(5)
                s.connect((ip, port))
                ctx = av.CodecContext.create("h264", "r")
                while self._running:
                    chunk = s.recv(65536)
                    if not chunk:
                        raise ConnectionError("stream closed")
                    try:
                        for pkt in ctx.parse(chunk):
                            for frame in ctx.decode(pkt):
                                img = frame.to_ndarray(format="bgr24")
                                self._visibility_sample = (time.monotonic(), img)
                                self._frame = img
                                self._frame_seq += 1
                                self._last_frame_ts = time.time()
                                self.last_error = ""
                    except Exception:
                        ctx = av.CodecContext.create("h264", "r")  # 解码器状态坏了就重建
            except Exception as e:
                self.last_error = f"video loop: {e!r}"
                time.sleep(1)
            if time.time() - self._last_frame_ts > 5:
                try:
                    self.ep.camera._video_stream(1, "360p")
                except Exception:
                    pass
                time.sleep(0.5)

    def _sub_arm(self):
        def _on_arm(pos):
            self._arm_pos = pos
            self._arm_ts = time.time()
            self._last_telemetry_ts = time.time()

        try:
            self.ep.robotic_arm.sub_position(freq=20, callback=_on_arm)
        except Exception:
            pass

    def _sub_gripper(self):
        def _on_grip(st):
            self._gripper_status = st
            self._grip_ts = time.time()
            self._last_telemetry_ts = time.time()

        try:
            self.ep.gripper.sub_status(freq=5, callback=_on_grip)
        except Exception:
            pass

    def _sub_battery(self):
        def _on_bat(p):
            self._battery = p
            self._last_telemetry_ts = time.time()

        try:
            self.ep.battery.sub_battery_info(freq=1, callback=_on_bat)
        except Exception:
            pass

    def _sub_chassis(self):
        """订阅底盘里程计与航向角（20Hz），供线性速度闭环移动使用。"""
        def _on_pos(pos):
            try:
                self._chassis_pos = (float(pos[0]), float(pos[1]), float(pos[2]))
                now = time.time()
                self._pos_ts = now
                self._last_telemetry_ts = now
            except Exception:
                pass

        def _on_att(att):
            try:
                self._chassis_yaw = float(att[0])
                now = time.time()
                self._att_ts = now
                self._last_telemetry_ts = now
            except Exception:
                pass

        try:
            self.ep.chassis.sub_position(cs=1, freq=20, callback=_on_pos)
        except Exception:
            pass
        try:
            self.ep.chassis.sub_attitude(freq=20, callback=_on_att)
        except Exception:
            pass

    def _start_keepalive(self):
        if self._keepalive_thread is None or not self._keepalive_thread.is_alive():
            self._keepalive_thread = threading.Thread(target=self._keepalive_loop, daemon=True)
            self._keepalive_thread.start()

    def _keepalive_loop(self):
        """SDK 连接保活：空闲且遥测静默超阈值时轻量探测，连续失败 2 次主动触发重连。"""
        while self._running:
            time.sleep(self._keepalive_interval)
            if not self._running or not self.connected or self.ep is None:
                continue
            if self._drive_active or self._arm_running:
                continue  # 遥控行驶或机械臂连动中不发同步探测，避免抢占 SDK 通道
            last_ok = max(self._last_telemetry_ts, self._last_cmd_ts, self._last_frame_ts)
            if time.time() - last_ok < self._keepalive_stale:
                self._keepalive_failures = 0
                continue
            if not self._lock.acquire(blocking=False):
                continue  # 正有动作在执行，不抢锁
            need_reset = False
            try:
                ver = self.ep.get_version()
                if not ver:
                    raise RuntimeError("get_version 超时返回空")
                self._last_telemetry_ts = time.time()
                self._keepalive_failures = 0
            except Exception as e:
                self._keepalive_failures += 1
                audit("keepalive_warn", failures=self._keepalive_failures, error=repr(e))
                if self._keepalive_failures >= 2:
                    audit("keepalive_failed", failures=self._keepalive_failures)
                    need_reset = True
            finally:
                self._lock.release()
            if need_reset:
                self._mark_unhealthy("SDK 心跳保活连续失败，连接已重置")

    def close(self):
        self._running = False
        try:
            self.ep.camera._video_stream(0, "360p")
            self.ep.camera._stream_sdk(0, "360p")
        except Exception:
            pass
        try:
            self.ep.close()
        except Exception:
            pass
        self.connected = False

    def battery(self):
        if self._battery is None:
            return None
        return int(self._battery)

    # ---------- 状态 ----------
    def state(self):
        age = round(time.time() - self._last_telemetry_ts, 1) if self._last_telemetry_ts else None
        sample = self._visibility_sample
        return {"mode": "real", "connected": self.connected, "battery": self.battery(),
                "arm_pos": self._arm_pos, "gripper_status": self._gripper_status,
                "chassis_pos": self._chassis_pos,
                "chassis_yaw": self._chassis_yaw, "yaw_scale": self._yaw_scale,
                "last_error": self.last_error,
                "odom_pose": self._fresh_pose(),
                "arm_age_s": time.time() - self._arm_ts if self._arm_ts else None,
                "grip_age_s": time.time() - self._grip_ts if self._grip_ts else None,
                "frame_age_s": time.monotonic() - sample[0] if sample else None,
                "telemetry_age_s": age, "keepalive_failures": self._keepalive_failures}

    def frame_jpeg(self):
        """按解码帧序号缓存 JPEG（质量 75），同一帧不重复编码，大幅降低 GIL 占用。"""
        frame = self._frame
        seq = self._frame_seq
        if frame is None:
            return None
        if self._jpeg_seq == seq and self._jpeg_cache is not None:
            return self._jpeg_cache
        with self._jpeg_lock:
            if self._jpeg_seq == seq and self._jpeg_cache is not None:
                return self._jpeg_cache
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
            if not ok:
                return self._jpeg_cache
            self._jpeg_cache = buf.tobytes()
            self._jpeg_seq = seq
            return self._jpeg_cache

    # ---------- 动作 ----------
    def require_visibility(self):
        sample = self._visibility_sample
        if not self.connected or sample is None or time.monotonic() - sample[0] > MAX_AUTONOMOUS_FRAME_AGE_S:
            raise AutonomyBlocked()
        _check_image(sample[1])

    def _fresh_pose(self):
        if (self._chassis_pos is None or self._chassis_yaw is None
                or not 0 <= time.time() - min(self._pos_ts, self._att_ts) <= 0.25):
            return None
        return (*self._chassis_pos[:2], self._chassis_yaw)

    def _stopped_progress(self, start, x, y, z):
        if not start or (z and abs(self._yaw_scale - 1.0) > 1e-4):
            return None
        # Two fresh post-stop readings must agree. Never substitute elapsed time.
        stopped = time.time()
        time.sleep(0.12)
        first = self._fresh_pose()
        sample_time = min(self._pos_ts, self._att_ts)
        if not first or sample_time <= stopped:
            return None
        time.sleep(0.10)
        last = self._fresh_pose()
        if (not last or min(self._pos_ts, self._att_ts) <= sample_time
                or math.hypot(last[0] - first[0], last[1] - first[1]) > 0.005
                or abs(unwrap_angle_deg(last[2], first[2])) > 0.5):
            return None
        return estimate_progress(start, last, x, y, z)

    def _wait_sdk_move(self, action, timeout):
        # The optional SDK mode blocks in wait_for_completed, outside our speed loop.
        finished = threading.Event()
        blocked = []

        def watch():
            while not finished.wait(0.05):
                try:
                    self.require_visibility()
                except AutonomyBlocked as exc:
                    blocked.append(exc)
                    try:
                        self.ep.chassis.stop()
                    except Exception as error:
                        audit("sdk_stop_error", error=repr(error))
                        try:
                            self.ep.chassis.drive_speed(x=0.0, y=0.0, z=0.0)
                        except Exception as stop_error:
                            audit("zero_speed_error", error=repr(stop_error))
                    return

        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            ok = action.wait_for_completed(timeout=timeout)
        finally:
            finished.set()
            watcher.join(timeout=0.5)
            if blocked:
                # Some SDK versions raise when stop() interrupts the wait.
                raise blocked[0]
        return ok

    def _linear_translate(self, x, y, speed, t_out, target_yaw=None, autonomous=False):
        """使用 drive_speed + 里程计闭环 + 全局航向锁定(target_yaw) 进行平滑直线平移。"""
        dist = math.hypot(x, y)
        if dist < 1e-3:
            return
        ux, uy = x / dist, y / dist
        use_odom = (self._chassis_pos is not None) and (time.time() - self._pos_ts < 1.0)
        use_yaw = (self._chassis_yaw is not None) and (time.time() - self._att_ts < 1.0)
        x0, y0 = (self._chassis_pos[0], self._chassis_pos[1]) if use_odom else (0.0, 0.0)
        yaw0 = float(target_yaw) if (target_yaw is not None and use_yaw) else (self._chassis_yaw if use_yaw else 0.0)
        t_start = time.time()
        est_dur = dist / speed
        # 防急起急停的末端柔和减速区间（最后 8cm 线性降速至 0.12 m/s）
        ramp_d = min(0.08, dist * 0.25)
        try:
            while True:
                if self._cancel_move.is_set():
                    audit("move_cancelled", phase="translate")
                    return
                if autonomous:
                    self.require_visibility()
                elapsed = time.time() - t_start
                if elapsed > t_out:
                    raise TimeoutError(f"linear translate 超过 {t_out:.1f}s 未完成")
                if use_odom and (time.time() - self._pos_ts < 1.0):
                    px, py, _ = self._chassis_pos
                    traveled = math.hypot(px - x0, py - y0)
                    rem = dist - traveled
                    if rem <= 0.008:
                        break
                    # 若里程计 1.5s 内完全无变化且时间已接近理论时长，退回时间兜底防失控
                    if traveled < 0.005 and elapsed >= max(1.5, est_dur * 1.1):
                        use_odom = False
                        continue
                    cur_spd = speed if rem > ramp_d else max(0.12, speed * (rem / max(ramp_d, 1e-3)))
                else:
                    rem_t = est_dur - elapsed
                    if rem_t <= 0.0:
                        break
                    cur_spd = speed if rem_t > 0.2 else max(0.12, speed * (rem_t / 0.2))
                # 全局航向锁死微调：抑制麦轮长距离微偏航（drive_speed +z 为顺时针右偏，yaw 右偏增大时给负 z 修正）
                vz_corr = 0.0
                if use_yaw and (time.time() - self._att_ts < 1.0):
                    yaw_err = unwrap_angle_deg(self._chassis_yaw, yaw0)
                    vz_corr = max(-18.0, min(18.0, -1.5 * yaw_err))
                self.ep.chassis.drive_speed(x=ux * cur_spd, y=uy * cur_spd, z=vz_corr)
                time.sleep(0.03)
        finally:
            try:
                self.ep.chassis.drive_speed(x=0.0, y=0.0, z=0.0)
            except Exception:
                pass
            if not self._cancel_move.is_set():
                time.sleep(0.05)

    def _linear_rotate(self, z_deg, z_speed, t_out, target_yaw=None, autonomous=False):
        """使用 40Hz drive_speed + 有符号航向角闭环 + 全局目标角锁死(target_yaw) 进行精准平滑旋转。"""
        raw_target = abs(float(z_deg))
        if raw_target < 0.5:
            return
        scale = max(0.80, min(1.35, float(getattr(self, "_yaw_scale", 1.0))))
        target = raw_target * scale
        # RoboMaster SDK drive_speed: +z 为顺时针右转(yaw增大)，-z 为逆时针左转(yaw减小)；/move 约定 z>0 左转、z<0 右转
        direction = -1.0 if z_deg > 0 else 1.0
        use_yaw = (self._chassis_yaw is not None) and (time.time() - self._att_ts < 1.0)
        # 当 yaw_scale==1 且单步 <=135° 且指定全局 target_yaw 时，直接闭环锁死到绝对航向，零累计误差
        use_abs_yaw = (target_yaw is not None) and use_yaw and (raw_target <= 135.0) and (abs(scale - 1.0) < 1e-4)
        prev_yaw = self._chassis_yaw if use_yaw else 0.0
        turned = 0.0
        t_start = time.time()
        est_dur = target / z_speed
        ramp_deg = min(22.0, target * 0.3)
        trim_ticks = 0
        try:
            while True:
                if self._cancel_move.is_set():
                    audit("move_cancelled", phase="rotate")
                    return
                if autonomous:
                    self.require_visibility()
                elapsed = time.time() - t_start
                if elapsed > t_out:
                    raise TimeoutError(f"linear rotate 超过 {t_out:.1f}s 未完成")
                if use_yaw and (time.time() - self._att_ts < 1.0):
                    cur_yaw = self._chassis_yaw
                    turned += unwrap_angle_deg(cur_yaw, prev_yaw) * direction
                    prev_yaw = cur_yaw
                    rem = (unwrap_angle_deg(float(target_yaw), cur_yaw) * direction) if use_abs_yaw else (target - turned)
                    if -1.2 <= rem <= 0.5:
                        break
                    if rem < -1.2:
                        # 轻微过冲时柔和回拉修正（最多 12 个周期，防震荡）
                        trim_ticks += 1
                        if trim_ticks > 12:
                            break
                        trim_zs = max(8.0, min(20.0, abs(rem) * 2.5))
                        self.ep.chassis.drive_speed(x=0.0, y=0.0, z=-direction * trim_zs)
                        time.sleep(0.025)
                        continue
                    if turned < 1.0 and elapsed >= max(1.5, est_dur * 1.1):
                        use_yaw = False
                        use_abs_yaw = False
                        continue
                    cur_zs = z_speed if rem > ramp_deg else max(10.0, z_speed * (rem / max(ramp_deg, 1e-3)))
                else:
                    rem_t = est_dur - elapsed
                    if rem_t <= 0.0:
                        break
                    cur_zs = z_speed if rem_t > 0.25 else max(10.0, z_speed * (rem_t / 0.25))
                self.ep.chassis.drive_speed(x=0.0, y=0.0, z=direction * cur_zs)
                time.sleep(0.025)
        finally:
            try:
                self.ep.chassis.drive_speed(x=0.0, y=0.0, z=0.0)
            except Exception:
                pass
            if not self._cancel_move.is_set():
                time.sleep(0.08)
            audit("rotate_done", target_deg=round(raw_target, 2), effective_deg=round(target, 2),
                  turned_deg=round(turned, 2), target_yaw=target_yaw, yaw_scale=scale,
                  dur_s=round(time.time() - t_start, 2))

    def move(self, x, y, z, wait=True, speed=0.5, z_speed=90, timeout=None, target_yaw=None, autonomous=False):
        speed = max(0.1, min(1.5, float(speed)))
        z_speed = max(10.0, min(180.0, float(z_speed)))
        t_out = float(timeout) if timeout is not None else calc_move_timeout(x, y, z, speed, z_speed)
        move_mode = os.environ.get("EP_MOVE_MODE", "linear").strip().lower()
        audit("move", mode="real", impl=move_mode, x=x, y=y, z=z, wait=wait,
              speed=speed, z_speed=z_speed, timeout=t_out, target_yaw=target_yaw, autonomous=autonomous)
        self._cancel_move.clear()
        started = False
        try:
            with self._lock:
                if autonomous:
                    self.require_visibility()
                origin = self._fresh_pose() if autonomous else None
                started = True
                if move_mode == "sdk":
                    action = self.ep.chassis.move(x=x, y=y, z=z, xy_speed=speed, z_speed=z_speed)
                    if wait:
                        ok = (self._wait_sdk_move(action, t_out) if autonomous
                              else action.wait_for_completed(timeout=t_out))
                        completed = getattr(action, "is_completed", True)
                        if ok is False or completed is False:
                            try:
                                self.ep.chassis.stop()
                            except Exception:
                                pass
                            raise TimeoutError(f"move 超过 {t_out:.1f}s 未完成（SDK 动作未回报完成）")
                else:
                    # 默认：drive_speed 连续线性速度控制 + 里程计/航向角实时闭环（与按住 W 一致）
                    if math.hypot(float(x), float(y)) >= 1e-3:
                        self._linear_translate(float(x), float(y), speed, t_out, target_yaw=target_yaw, autonomous=autonomous)
                    if not self._cancel_move.is_set() and abs(float(z)) >= 0.5:
                        self._linear_rotate(float(z), z_speed, t_out, target_yaw=target_yaw, autonomous=autonomous)
            self._last_cmd_ts = time.time()
            self._keepalive_failures = 0
            return True
        except AutonomyBlocked as exc:
            # A partially executed move must never be replayed as a full step.
            exc.motion_interrupted = started
            if started:
                exc.progress = self._stopped_progress(origin, x, y, z)
            raise
        except Exception as e:
            audit("move_timeout_or_err", error=repr(e), timeout=t_out)
            self._mark_unhealthy(f"move 超时/失败（{e}），连接需重置")
            raise

    def _start_drive_loop(self):
        """启动常驻底盘速度发送线程：按住 20Hz 平滑下发，松手单次发 0 速度且不销毁线程。"""
        if self._drive_thread is None or not self._drive_thread.is_alive():
            self._drive_running = True
            self._drive_thread = threading.Thread(target=self._drive_loop, daemon=True)
            self._drive_thread.start()

    def _accept_drive_seq(self, seq):
        """2 秒窗口内拒绝乱序旧包；超过窗口（如网页刷新/新标签页重置序号）自动重置，避免永久锁死。"""
        now = time.time()
        if seq is None:
            self._drive_seq_ts = now
            return True
        s = int(seq)
        if s < self._drive_seq and (now - self._drive_seq_ts) < 2.0:
            return False
        self._drive_seq = s
        self._drive_seq_ts = now
        return True

    def drive_hold(self, x, y, z, seq=None):
        """按住走：常驻线程 20Hz 下发速度，支持单调递增 seq 防止旧松手包覆盖新按键。"""
        with self._drive_state_lock:
            if not self._accept_drive_seq(seq):
                return False
            self._drive = (float(x), float(y), float(z))
            self._drive_deadline = time.time() + 1.5
            self._drive_active = bool(x or y or z)
        self._last_cmd_ts = time.time()
        self._start_drive_loop()
        audit("drive_hold", mode="real", x=x, y=y, z=z, seq=seq)
        return True

    def _drive_loop(self):
        was_moving = False
        while self._running and self._drive_running:
            with self._drive_state_lock:
                active = self._drive_active
                dx, dy, dz = self._drive
                deadline = self._drive_deadline
            if active and time.time() > deadline:
                with self._drive_state_lock:
                    self._drive = (0.0, 0.0, 0.0)
                    self._drive_active = False
                active = False
                dx = dy = dz = 0.0
                audit("drive_ttl_stop", mode="real")
            if active and (dx or dy or dz):
                was_moving = True
                if self._lock.acquire(timeout=0.05):
                    try:
                        self.ep.chassis.drive_speed(x=dx, y=dy, z=dz)
                    except Exception:
                        pass
                    finally:
                        self._lock.release()
                time.sleep(0.05)
            else:
                if was_moving:
                    was_moving = False
                    if self._lock.acquire(timeout=0.15):
                        try:
                            self.ep.chassis.drive_speed(x=0.0, y=0.0, z=0.0)
                        except Exception:
                            pass
                        finally:
                            self._lock.release()
                time.sleep(0.03)

    def _mark_unhealthy(self, reason):
        self.last_error = reason
        self.connected = False
        try:
            self.ep.close()
        except Exception:
            pass
        # 后台自动重连（最多 12 次，每次间隔 5 秒）
        if not self._reconnecting:
            self._reconnecting = True
            threading.Thread(target=self._auto_reconnect, daemon=True).start()

    def _auto_reconnect(self):
        from robomaster import robot as rm_robot
        for attempt in range(12):
            time.sleep(5)
            try:
                ep = rm_robot.Robot()
                ep.initialize(conn_type=os.environ.get("EP_CONN", "sta"))
                self._visibility_sample = None
                self._arm_ts = self._grip_ts = self._pos_ts = self._att_ts = 0.0
                self.connection_generation += 1
                self.ep = ep
                self.connected = True
                self.last_error = ""
                now = time.time()
                self._last_telemetry_ts = now
                self._last_cmd_ts = now
                self._keepalive_failures = 0
                audit("auto_reconnect_ok", attempt=attempt + 1)
                self._start_video()
                self._sub_battery()
                self._sub_arm()
                self._sub_gripper()
                self._sub_chassis()
                self._start_drive_loop()
                self._start_keepalive()
                break
            except Exception as e:
                self.last_error = f"自动重连中（{attempt+1}/12）: {e!r}"
        self._reconnecting = False

    def _hard_stop(self):
        """急停：立刻打断线性移动闭环、机械臂连动并停车，不无限等锁。"""
        self._cancel_move.set()
        with self._drive_state_lock:
            self._drive = (0.0, 0.0, 0.0)
            self._drive_active = False
        self._arm_running = False
        self._arm_dir = (0, 0)
        got = self._lock.acquire(timeout=0.3)
        try:
            # 拿不到锁也必须发停止（紧急路径，优先停车）
            self.ep.chassis.drive_speed(x=0.0, y=0.0, z=0.0)
            self.ep.chassis.stop()
            self.ep.gripper.pause()
        except Exception:
            pass
        finally:
            if got:
                self._lock.release()

    def stop_drive(self, seq=None):
        """松手停车：毫秒级清零速度目标，不销毁常驻线程、不发重型 chassis.stop()，防旧包覆盖新按键。"""
        with self._drive_state_lock:
            if not self._accept_drive_seq(seq):
                return False
            self._drive = (0.0, 0.0, 0.0)
            self._drive_active = False
        if self._lock.acquire(timeout=0.1):
            try:
                self.ep.chassis.drive_speed(x=0.0, y=0.0, z=0.0)
            except Exception:
                pass
            finally:
                self._lock.release()
        audit("stop_drive", mode="real", seq=seq)
        return True

    def stop(self):
        audit("stop", mode="real")
        self._hard_stop()

    def _auto_pause_gripper(self):
        """开合 1.5s 后后台自动发 pause，防止堵转过热触发固件保护。"""
        if not self.connected or self.ep is None:
            return
        if self._gripper_lock.acquire(timeout=0.2):
            try:
                self.ep.gripper.pause()
            except Exception:
                pass
            finally:
                self._gripper_lock.release()

    def grab(self, action, power=80, autonomous=False):
        """机械爪直发开合/暂停（独立轻锁、零 sleep、1.5s 后台自动停爪防堵转过热）。"""
        pwr = max(10, min(100, int(power)))
        with self._gripper_lock:
            if autonomous:
                self.require_visibility()
            if self._gripper_timer is not None:
                try:
                    self._gripper_timer.cancel()
                except Exception:
                    pass
                self._gripper_timer = None
            if action == "open":
                res = self.ep.gripper.open(power=pwr)
            elif action == "pause":
                res = self.ep.gripper.pause()
            else:
                res = self.ep.gripper.close(power=pwr)
            sdk_ok = True if res is None else bool(res)
            if action in ("open", "close") and self.connected and self._running:
                t = threading.Timer(1.5, self._auto_pause_gripper)
                t.daemon = True
                t.start()
                self._gripper_timer = t
        audit("grab", mode="real", action=action, power=pwr, sdk_ok=sdk_ok, status=self._gripper_status)
        self._last_cmd_ts = time.time()
        return sdk_ok

    def arm_hold(self, dx_mm, dy_mm):
        """机械臂流式按住连动：后台 10Hz 直发 ProtoRoboticArmMove（自动回退快步进），1.0s 无心跳自动停。"""
        self._arm_dir = (int(dx_mm), int(dy_mm))
        self._arm_deadline = time.time() + 1.0
        self._last_cmd_ts = time.time()
        if self._arm_thread is None or not self._arm_thread.is_alive():
            self._arm_running = True
            self._arm_thread = threading.Thread(target=self._arm_loop, daemon=True)
            self._arm_thread.start()
        audit("arm_hold", mode="real", dx=int(dx_mm), dy=int(dy_mm))

    def stop_arm(self):
        self._arm_running = False
        self._arm_dir = (0, 0)
        audit("stop_arm", mode="real")

    def _send_arm_direct(self, dx_mm, dy_mm):
        """直发底层 ProtoRoboticArmMove（cmdset 0x33, cmdid 0x13），绕过重型 Action 队列。"""
        from robomaster import protocol
        proto = protocol.ProtoRoboticArmMove()
        proto._type = 0  # 相对位移
        proto._mask = 0x03
        proto._x = int(dx_mm)
        proto._y = int(dy_mm)
        proto._z = 0
        return self.ep.robotic_arm._send_sync_proto(proto)

    def _arm_loop(self):
        while self._arm_running:
            if time.time() > self._arm_deadline:
                self._arm_running = False
                self._arm_dir = (0, 0)
                audit("arm_ttl_stop", mode="real")
                return
            dx, dy = self._arm_dir
            if dx == 0 and dy == 0:
                time.sleep(0.05)
                continue
            used_direct = False
            with self._arm_lock:
                if self._arm_direct_ok:
                    try:
                        ok = self._send_arm_direct(dx, dy)
                        if ok:
                            used_direct = True
                            self._last_cmd_ts = time.time()
                        else:
                            self._arm_direct_ok = False
                            audit("arm_direct_fallback", reason="retcode_false")
                    except Exception as e:
                        self._arm_direct_ok = False
                        audit("arm_direct_fallback", reason=repr(e))
                if not used_direct:
                    try:
                        sx = int(math.copysign(min(30, max(15, abs(dx) * 2)), dx)) if dx else 0
                        sy = int(math.copysign(min(30, max(15, abs(dy) * 2)), dy)) if dy else 0
                        act = self.ep.robotic_arm.move(x=sx, y=sy)
                        act.wait_for_completed(timeout=2.0)
                        self._last_cmd_ts = time.time()
                    except Exception:
                        pass
            time.sleep(0.09 if used_direct else 0.02)

    def arm_move(self, x_mm, y_mm, wait=True, autonomous=False):
        audit("arm", mode="real", x=x_mm, y=y_mm, wait=wait)
        try:
            with self._arm_lock:
                if autonomous:
                    self.require_visibility()
                action = self.ep.robotic_arm.move(x=x_mm, y=y_mm)
                if wait:
                    ok = action.wait_for_completed(timeout=10)
                    if ok is False or getattr(action, "is_completed", True) is False:
                        raise TimeoutError("arm 超过 10s 未完成")
            self._last_cmd_ts = time.time()
            return True
        except AutonomyBlocked:
            raise
        except Exception:
            self._mark_unhealthy("arm 超时/失败，连接需重置")
            raise
