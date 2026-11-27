"""串口黑名单：多次握手都进不了产测的端口，判定为电脑上的其他设备，扫描时自动跳过。

规则：
- 端口能打开但没有产测应答 -> 记一次失败
- 端口打不开（被其他程序占用/无权限）-> 也记一次失败（这种端口不可能是当前可用的 DUT）
- 连续 FAIL_LIMIT 次失败后屏蔽，扫描时不再尝试
- 曾经成功进入过产测的端口 -> 记入白名单，永不因失败被跳过（保护真实设备）
- 端口物理消失后重新出现 -> 计数与白名单自动清零（可能是换了设备）
- 菜单【清除非产测端口记录（全量重扫）】-> 清空记录，重新给所有端口机会
"""
import json
import os
import threading

CONFIG_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config")
DEFAULT_PATH = os.path.join(CONFIG_DIR, "port_blacklist.json")
FAIL_LIMIT = 3


class PortBlacklist:
    def __init__(self, path=DEFAULT_PATH, limit=FAIL_LIMIT):
        self._path = path
        self._limit = limit
        self._fails = {}
        self._ok = set()        # 曾成功进过产测的端口（白名单）
        self._lock = threading.Lock()
        self._load()

    def _load(self):
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                if "fails" in data or "ok" in data:
                    self._fails = {str(k): int(v) for k, v in data.get("fails", {}).items()}
                    self._ok = {str(p) for p in data.get("ok", [])}
                else:
                    # 兼容旧版扁平格式 {端口: 失败次数}
                    self._fails = {str(k): int(v) for k, v in data.items()}
        except Exception:
            self._fails, self._ok = {}, set()

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"fails": self._fails, "ok": sorted(self._ok)},
                          f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)
        except Exception:
            pass

    def is_blocked(self, port):
        with self._lock:
            if port in self._ok:      # 曾成功进产测，保护它不被跳过
                return False
            return self._fails.get(port, 0) >= self._limit

    def fail_count(self, port):
        with self._lock:
            return self._fails.get(port, 0)

    def is_ok(self, port):
        """该端口是否曾成功进过产测（白名单：真实设备，永不因失败被跳过）。"""
        with self._lock:
            return port in self._ok

    def limit(self):
        return self._limit

    def blocked_ports(self):
        with self._lock:
            return sorted(p for p, n in self._fails.items()
                          if n >= self._limit and p not in self._ok)

    def report_ok(self, port):
        """成功进入产测：清零失败计数，并记入白名单（以后不再因失败被跳过）。"""
        with self._lock:
            changed = self._fails.pop(port, None) is not None
            if port not in self._ok:
                self._ok.add(port)
                changed = True
            if changed:
                self._save()

    def report_fail(self, port):
        """记一次失败；返回是否已达屏蔽阈值（白名单端口不算屏蔽）。"""
        with self._lock:
            if port in self._ok:
                return False
            n = self._fails.get(port, 0) + 1
            self._fails[port] = n
            self._save()
            return n >= self._limit

    def sync_ports(self, current_ports):
        """清理已从系统消失的端口记录（拔掉重插视为新设备，重新给机会）。"""
        current = set(current_ports)
        with self._lock:
            gone = [p for p in self._fails if p not in current]
            gone_ok = [p for p in self._ok if p not in current]
            for p in gone:
                self._fails.pop(p, None)
            for p in gone_ok:
                self._ok.discard(p)
            if gone or gone_ok:
                self._save()

    def clear(self):
        with self._lock:
            if self._fails or self._ok:
                self._fails = {}
                self._ok = set()
                self._save()


BLACKLIST = PortBlacklist()
