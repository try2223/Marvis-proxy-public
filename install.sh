#!/bin/sh
# 一条命令落地：sh install.sh [--check|--systemd]
# 真正的实现在 deploy/linux/install.sh（这里只是让根目录也能直接跑）。
exec sh "$(cd "$(dirname "$0")" && pwd)/deploy/linux/install.sh" "$@"
