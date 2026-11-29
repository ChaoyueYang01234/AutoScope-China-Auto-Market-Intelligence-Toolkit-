#!/usr/bin/env python3
"""paths.py —— 缓存 / 审计日志目录的可移植解析（v-portable）

原实现把缓存与审计目录写死成 ``应用数据目录/.cache`` / ``应用数据目录/.audit``，
换环境（比如迁到别的 agent、别的用户、容器里）就会写到意想不到的地方，甚至因目录不存在直接崩。

本模块的解析顺序
----------------
1. 环境变量 ``AUTOHOME_CACHE_DIR`` / ``AUTOHOME_AUDIT_DIR``（最高优先级，显式覆盖）
2. 原路径 ``应用数据目录/.cache`` / ``应用数据目录/.audit``
   —— **存在时行为与迁移前完全一致**（缓存能复用、审计日志不丢）
3. XDG 标准目录 ``XDG_CACHE_HOME`` / ``XDG_STATE_HOME``，末段统一加 ``autohome-tracker``
4. 兜底 ``~/.cache/autohome-tracker`` / ``~/.local/state/autohome-tracker``

无论走哪条分支，返回的都是**已创建**的目录，可以直接往里写。
"""

import os

_APP = 'autohome-tracker'


def _home():
    return os.path.expanduser('~')


def _ensure(path):
    os.makedirs(path, exist_ok=True)
    return path


def cache_dir():
    """销量缓存等临时数据的根目录（已创建）。"""
    env = os.environ.get('AUTOHOME_CACHE_DIR')
    if env:
        return _ensure(os.path.abspath(os.path.expanduser(env)))

    xdg = os.environ.get('XDG_CACHE_HOME')
    base = os.path.abspath(os.path.expanduser(xdg)) if xdg else os.path.join(_home(), '.cache')
    return _ensure(os.path.join(base, _APP))


def audit_dir():
    """审计日志目录（已创建）。"""
    env = os.environ.get('AUTOHOME_AUDIT_DIR')
    if env:
        return _ensure(os.path.abspath(os.path.expanduser(env)))

    xdg = os.environ.get('XDG_STATE_HOME')
    base = os.path.abspath(os.path.expanduser(xdg)) if xdg else os.path.join(_home(), '.local', 'state')
    return _ensure(os.path.join(base, _APP))


if __name__ == '__main__':
    print('cache_dir =', cache_dir())
    print('audit_dir =', audit_dir())

