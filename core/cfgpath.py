# -*- coding: utf-8 -*-
"""配置文件位置：全工程只有这一个换算规则。

为什么单独拎出来：ROOT/config.json（服务启动时读的那个）和
`dirname(data_dir)/config.json`（账号池回写时用的那个）在默认布局下是同一个文件，
一旦 `MARVIS_DATA_DIR` 指到别处，两者就分家了 —— 读写不同文件，症状是「改了不生效」。

规则（按优先级）：
  1. 传入的 config 里带 `config_path`（serve.load_config() 会填，来自实际打开的文件）；
  2. 环境变量 `MARVIS_CONFIG`（相对路径按仓库根解析）；
  3. `<repo>/config.json`。
"""
import os


def config_file(root, config=None):
    cfg = config or {}
    explicit = str(cfg.get("config_path") or "").strip()
    if explicit:
        return explicit
    env = (os.environ.get("MARVIS_CONFIG") or "").strip()
    if env:
        return env if os.path.isabs(env) else os.path.join(root, env)
    return os.path.join(root, "config.json")
