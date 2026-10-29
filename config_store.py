# config_store.py
import json
import os

DEFAULT_PATH = os.path.join(os.path.dirname(__file__), "config", "config.json")

def load(path=DEFAULT_PATH):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise RuntimeError(f"配置文件缺失: {path}")
    except json.JSONDecodeError as e:
        raise RuntimeError(f"配置文件损坏 {path}: {e}") from e

def save(cfg, path=DEFAULT_PATH):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)