"""双区离线回放。只接收合成反馈，绝不连接控制服务或写入正式物体账本。"""
from dataclasses import replace
import math
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import threading

from . import auto_grasp as ag
from .object_ledger import ObjectLedger, WorldObservation
from .tidy import TAGS, select_zone


CASES = {
    "normal": "全流程", "unknown": "区域未知", "conflict": "规则冲突",
    "empty": "夹爪闭合但抓空", "dropped": "途中掉落", "blocked": "路径受阻",
    "wrong_tag": "停靠编号错误", "hidden_tag": "放置后目标标被遮挡",
    "release": "释放失败", "outside": "落点越界", "return": "返航偏差超限",
}
# 只在仿真坐标系内使用，单位 m。原点 (0,0)，+x 向前，+y 向左。
LANDINGS = {"A": (1.0, 0.4), "B": (1.0, -0.4)}
SOURCE_X = 0.62
# 现有控制器中的求解器使用进程默认 Z3 上下文，串行运行本模块的回放。
_REPLAY_LOCK = threading.Lock()


class SimulatedRobot:
    """执行抓取控制器实际发出的相对步长，只更新内存中的姿态。"""
    def __init__(self, item, scenario):
        self.item = item
        self.scenario = scenario
        self.x = self.y = 0.0
        self.arm = list(ag.ARM_PATROL_POS)
        self.closed = False
        self.history = []
        self.detections = []

    def ctrl(self, path, method="GET", body=None):
        if path == "/state":
            return dict(mode="simulation", connected=True, estop=False, battery=90,
                        arm_pos=self.arm.copy(), queue={"size": 0},
                        gripper_status="closed" if self.closed else "open")
        self.history.append(dict(path=path, body=body))
        if path == "/move":
            # 这里的夹取场景均为正对物品，无旋转。控制服务的 +y 向右。
            if body.get("z", 0):
                raise ValueError("此回放仅支持固定朝向")
            self.x += body["x"]
            self.y -= body["y"]
        elif path == "/arm":
            self.arm[0] += body["x_mm"]
            self.arm[1] += body["y_mm"]
        elif path == "/grab":
            self.closed = body["action"] == "close" or (
                self.closed and self.scenario == "release")
        elif path != "/stop":
            raise ValueError("未实现的模拟动作")
        return {"ok": True, "gripper_status": "closed" if self.closed else "open"}

    def move_to(self, x, y):
        self.ctrl("/move", "POST", {"x": round(x - self.x, 4),
                                      "y": round(self.y - y, 4), "z": 0})

    def detect(self, jpg, prompt, max_dist_m):
        distance = round(SOURCE_X - self.x, 4)
        self.detections.append(distance)
        return [dict(label=self.item, score=0.95, box=[300, 140, 340, 270],
                     dist_m=distance, zone="ground_target", center_offset=0.0,
                     graspable=True)], []


def _ledger_at(path):
    def connect():
        c = sqlite3.connect(path)
        c.row_factory = sqlite3.Row
        return c
    # 独立数据库和标定路径，避免读取实验室数据库及个人标定。
    return ObjectLedger(conn_factory=connect, fov_lock_path=str(path.with_suffix(".json")))


def _observe(ledger, item, x, y, *, first=False):
    robot_x = 0 if first else x - 0.3
    obs = WorldObservation(item, 0.95, robot_x, y, 0, x - robot_x, 0.5)
    return ledger.ingest_frame(robot_x, y, 0, [obs], verify_frustum=False)


def replay(profile, item, zones, scenario="normal", predict=None, *, strategy="direct"):
    if scenario not in CASES:
        raise ValueError("未知回放场景")
    if scenario == "unknown":
        profile = replace(profile, mapping={item: "C"})
    if scenario == "conflict":
        profile = replace(profile, mapping={item: "A", f" {item} ": "B"})
    decision = select_zone(profile, item, zones, predict, strategy=strategy)
    zone = decision["zone"]
    robot = SimulatedRobot(item, scenario)
    result = dict(mode="simulation", scenario=scenario, decision=decision,
                  outcome="review", steps=[], ledger={"status": "unchanged"},
                  commands=robot.history, distances_m=robot.detections)

    def record(stage, detail, ok=True):
        result["steps"].append(dict(stage=stage, ok=ok, detail=detail))

    def stop(stage, reason, uncertain=False):
        if robot.history:
            robot.ctrl("/stop", "POST")
        if uncertain:
            result["ledger"]["status"] = "needs_review"
        record(stage, reason, False)
        return result

    if not zone:
        return stop("选区", decision["reason"])
    record("选区", f"{zone} 区 · {zones[zone]['name']}")
    with _REPLAY_LOCK, TemporaryDirectory(prefix="epcare-replay-") as temp:
        ledger = _ledger_at(Path(temp) / "ledger.db")
        original = _observe(ledger, item, SOURCE_X, 0, first=True)["created_ids"][0]
        result["ledger"]["origin_id"] = original
        # 注入合成检测框和距离，控制器自行完成步进、C3 检查和分段伸臂。
        ctl = ag.AutoGraspController(ctrl_fn=robot.ctrl, frame_fn=lambda: None,
                                     detect_fn=robot.detect, shot_dir=temp, root_dir=temp,
                                     sleep_fn=lambda _: None)
        grasp = ctl.run(query=item, prompt=item, drop_after=False, scan_if_missing=False)
        checks = grasp["z3_checks"]
        result["checks"] = checks
        if (grasp["status"] != "finished" or not all(c["ok"] for c in checks)
                or not any(c["action"] == "grab" for c in checks)):
            return stop("靠近与抓取", "抓取流程或安全校验未通过", True)
        record("靠近", f"模拟距离 {SOURCE_X:.2f} → {robot.detections[-1]:.2f} m")
        lifted = robot.closed and tuple(robot.arm) == ag.ARM_CARRY_POS and scenario != "empty"
        if not lifted:
            return stop("抓取", "未确认物品离地")
        record("抓取", "已确认模拟离地信号")
        if scenario == "blocked":
            return stop("运输", "路径受阻，保持夹持并请求接管", True)
        x, y = LANDINGS[zone]
        robot.move_to(robot.x, y)
        if scenario == "dropped":
            return stop("运输", "夹持丢失，物品位置待核", True)
        robot.move_to(x - 0.3, y)
        tag = TAGS[zone] if scenario != "wrong_tag" else 1 - TAGS[zone]
        if tag != TAGS[zone]:
            return stop("停靠", "墙标与目标区域不符，禁止释放", True)
        record("停靠", f"模拟墙标 ID {tag} 相符")
        released = ctl.execute_release_sequence(grasp, mode="simulation")
        if not released or robot.closed:
            return stop("放置", "未确认释放，账本待核", True)
        if scenario == "hidden_tag":
            return stop("放置", "目标标被遮挡，不能凭另一侧墙标推定入区", True)
        # 合成落点与物品外接矩形，须整体在 60 × 50 cm 的模拟区域内。
        px, py = robot.x + 0.3, robot.y + (0.28 if scenario == "outside" else 0)
        if abs(px - x) + 0.05 > 0.25 or abs(py - y) + 0.05 > 0.30:
            return stop("放置", "物品投影越界，落点待核", True)
        record("放置", f"确认释放且完全落入 {zone} 区")
        # 两帧独立模拟的原位置空视野，随后记录新位置，核对旧、新状态。
        for _ in range(2):
            ledger.ingest_frame(0, 0, 0, [], miss_threshold=2)
        _observe(ledger, item, px, py)
        before = ledger.get_object(original)
        current = ledger.list_objects(status="present")
        if (before["status"] != "moved_or_cleared" or len(current) != 1
                or current[0]["id"] == original
                or math.hypot(current[0]["x_m"] - x, current[0]["y_m"] - y) > 0.01):
            return stop("账本", "未核实原位置清空或新位置写入", True)
        result["ledger"].update(status="placed", zone=zone, new_id=current[0]["id"])
        record("账本", f"临时账本已核实原位置清空和 {zone} 区新位置")
        robot.move_to(0, y)
        robot.move_to(0.12 if scenario == "return" else 0, 0)
        error = round(math.hypot(robot.x, robot.y), 3)
        result["return_error_m"] = error
        if error > 0.05:
            return stop("返航", "模拟返航偏差超出 5 cm，保留已核实的落点")
        record("返航", "回到仿真原点")
        result["outcome"] = "completed"
        return result
